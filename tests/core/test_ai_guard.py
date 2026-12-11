"""Guardiano dell'AI e modalità «solo gratuito». Fornitore FINTO, orologio finto: nessuna rete, nessuna attesa vera."""
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from budget.core import ai_guard
from budget.core.categorize import ai
from budget.core.db.connection import transaction
from tests.core.test_ai_categorize import GOOD, _Resp, _tx

UTC = timezone.utc
T0 = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)      # 11:00 in Italia, 02:00 dell'11 dicembre sul Pacifico


class Clock:
    """Orologio finto: `sleep` non aspetta, sposta solo l'ora in avanti."""

    def __init__(self, start=T0):
        self.t, self.slept = start, []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += timedelta(seconds=seconds)


class FakeNotifier:
    name, sensitive_ok = "finto", True

    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)


def _cfg(**kw):
    c = dict(ai.DEFAULTS, enabled=True)             # free_only = True come da predefinito
    c.update(kw)
    return c


def _guard(conn, cfg, clock):
    return ai_guard.Guard(conn, cfg, now=clock.now, sleep=clock.sleep)


def _keys(conn, n, name="Bar Finto"):
    with transaction(conn):
        for i in range(n):
            _tx(conn, f"{name} {chr(65 + i // 26)}{chr(65 + i % 26)}")


def test_free_only_is_default_and_forces_limits():
    assert ai.DEFAULTS["free_only"] is True and ai.DEFAULTS["free_daily_calls"] == 20
    assert ai.DEFAULTS["free_min_interval_seconds"] == 15
    lim = ai_guard.limits(_cfg(grounding=True, daily_searches=100, daily_calls=50))
    assert lim == {"free_only": True, "grounding": False, "daily_searches": 0, "daily_calls": 20, "min_interval": 15.0}
    assert ai_guard.limits(_cfg(daily_calls=5))["daily_calls"] == 5                      # min(daily_calls, free_daily_calls)
    assert ai_guard.limits(_cfg(free_daily_calls=200, daily_calls=50))["daily_calls"] == 50
    assert ai_guard.limits({"daily_calls": 50, "grounding": True})["grounding"] is False  # free_only mancante = attivo
    off = ai_guard.limits(_cfg(free_only=False, grounding=True, daily_searches=7, daily_calls=50))
    assert off == {"free_only": False, "grounding": True, "daily_searches": 7, "daily_calls": 50, "min_interval": 0.0}


def test_ai_settings_shows_effective_values():
    s = SimpleNamespace(section=lambda name: {"enabled": True, "grounding": True, "daily_searches": 100} if name == "ai" else {})
    cfg = ai.ai_settings(s)
    assert cfg["free_only"] and cfg["grounding"] is False and cfg["daily_searches"] == 0 and cfg["daily_calls"] == 20
    assert cfg["configured_daily_calls"] == 50 and cfg["configured_grounding"] is True
    s2 = SimpleNamespace(section=lambda name: {"free_only": False, "grounding": True, "model": "gemini-flash-lite-finto"})
    cfg2 = ai.ai_settings(s2)
    assert cfg2["grounding"] is True and cfg2["daily_calls"] == 50 and cfg2["model"] == "gemini-flash-lite-finto"


def test_effective_cap_is_20_with_free_only(conn):
    _keys(conn, 25)
    clock, fake = Clock(), ai.FakeProvider()
    cfg = _cfg(batch_size=1, daily_calls=50)
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock))
    assert len(fake.requests) == 20 and r.calls == 20 and r.stopped == "tetto giornaliero di 20 richieste raggiunto"
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 20
    again = ai.FakeProvider()
    assert ai.run_ai(conn, again, cfg, guard=_guard(conn, cfg, clock)).calls == 0 and again.requests == []


def test_minimum_pause_between_requests_without_real_waiting(conn):
    _keys(conn, 3)
    clock = Clock()
    cfg = _cfg(batch_size=1)
    ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock))
    assert clock.slept == [15.0, 15.0]                       # prima richiesta subito, poi 15 s tra una e l'altra
    # la pausa vale anche tra un giro e il successivo (è salvata nel database)
    _keys(conn, 1, "Farmacia Finta")
    clock.t += timedelta(seconds=4)
    ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock))
    assert clock.slept[2] == pytest.approx(11.0)
    _keys(conn, 1, "Pizzeria Finta")
    clock.t += timedelta(seconds=60)                         # già passato abbastanza tempo: nessuna attesa
    ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock))
    assert len(clock.slept) == 3
    c2 = Clock()                                             # pausa configurabile
    cfg2 = _cfg(batch_size=1, free_min_interval_seconds=30)
    _keys(conn, 2, "Supermercato Finto")
    c2.t = clock.t + timedelta(hours=1)
    ai.run_ai(conn, ai.FakeProvider(), cfg2, guard=_guard(conn, cfg2, c2))
    assert c2.slept == [30.0]


def _http_error(code, headers=None):
    return urllib.error.HTTPError("u", code, "x", headers or {}, io.BytesIO(b'{"error": "finto"}'))


def test_gemini_no_retry_on_429_with_free_only_but_still_on_5xx(monkeypatch):
    sent, slept = [], []
    answers = [_http_error(429, {"Retry-After": "1"})]

    def fake_open(req, timeout):
        sent.append(1)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return _Resp(a)

    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    p = ai.GeminiProvider("chiave-finta", "gemini-3.8-flash", sleep=slept.append, free_only=True, min_delay=15)
    with pytest.raises(ai.AIRateLimited) as e:
        p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert len(sent) == 1 and slept == [] and e.value.calls == 1          # una sola richiesta, nessun nuovo tentativo
    answers[:] = [_http_error(503), _http_error(500),
                  json.dumps({"candidates": [{"content": {"parts": [{"text": GOOD}]}}],
                              "usageMetadata": {"promptTokenCount": 321, "candidatesTokenCount": 45}}).encode()]
    r = p.classify([{"id": 1, "chiave": "X"}], "- A › B", grounding=False)
    assert slept == [15.0, 15.0] and r.calls == 3 and (r.tokens_in, r.tokens_out) == (321, 45)
    # build_provider passa sempre la modalità presa dalla configurazione
    s = SimpleNamespace(get=lambda k, d=None: "chiave-finta")
    assert ai.build_provider(s, _cfg()).free_only is True and ai.build_provider(s, _cfg()).min_delay == 15
    assert ai.build_provider(s, _cfg(free_only=False)).free_only is False


def test_429_suspends_until_pacific_reset_and_survives_restart(conn):
    _keys(conn, 3)
    clock, fake = Clock(), ai.FakeProvider(rate_limit_after=1)
    cfg = _cfg(batch_size=1)
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock))
    assert len(fake.requests) == 2 and r.saved == 1                        # la seconda riceve 429: ci si ferma lì
    assert "sospesa fino alle 12/12/2026 09:00" in r.stopped
    st = ai_guard.state(conn)
    assert st["suspended_until"] == "2026-12-12T08:00:00.000Z"             # mezzanotte del Pacifico = 09:00 italiane
    assert "429" in st["last_429"] and st["last_429_at"]
    u = ai_guard.usage(conn, now=clock.now())
    assert u["calls"] == 2 and u["rate_limited"] == 1 and u["errors"] == 1
    # «riavvio»: guardiano e fornitore nuovi, lo stato è nel database → nessuna chiamata
    clock.t += timedelta(hours=5)
    later = ai.FakeProvider()
    r2 = ai.run_ai(conn, later, cfg, guard=_guard(conn, cfg, clock))
    assert later.requests == [] and "sospesa" in r2.stopped
    with pytest.raises(ai_guard.AIBlocked) as e:
        _guard(conn, cfg, clock).call(lambda: 1 / 0, feature="riepilogo mensile")   # vale per qualsiasi funzione futura
    assert e.value.why == "suspended"
    # dopo il reset riparte da sola, con i contatori del nuovo giorno
    clock.t = datetime(2026, 12, 12, 8, 0, 1, tzinfo=UTC)
    ok = ai.FakeProvider()
    r3 = ai.run_ai(conn, ok, cfg, guard=_guard(conn, cfg, clock))
    assert len(ok.requests) == 2 and r3.stopped is None
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 2 and ai_guard.suspended_until(conn, clock.now()) is None


def test_no_suspension_when_free_only_is_off(conn):
    _keys(conn, 2)
    clock = Clock()
    cfg = _cfg(batch_size=1, free_only=False)
    r = ai.run_ai(conn, ai.FakeProvider(rate_limit_after=0), cfg, guard=_guard(conn, cfg, clock))
    assert "riprovo al prossimo giro" in r.stopped and ai_guard.suspended_until(conn, clock.now()) is None
    assert ai_guard.usage(conn, now=clock.now())["rate_limited"] == 1


def test_quota_day_and_reset_follow_pacific_time():
    # 07:30 UTC dell'11 dicembre: in Italia è già l'11 (08:30), sul Pacifico è ancora il 10 (23:30)
    early = datetime(2026, 12, 11, 7, 30, tzinfo=UTC)
    assert ai_guard.quota_day(early) == "2026-12-10" and ai_guard.quota_day(T0) == "2026-12-11"
    assert ai_guard.next_reset(early) == datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
    assert ai_guard.local_str(ai_guard.next_reset(early)) == "11/12/2026 09:00"
    summer = datetime(2026, 7, 15, 12, 0, tzinfo=UTC)                       # ora legale in entrambi i fusi
    assert ai_guard.next_reset(summer) == datetime(2026, 7, 16, 7, 0, tzinfo=UTC)
    assert ai_guard.local_str(ai_guard.next_reset(summer)) == "16/07/2026 09:00"


def test_daily_counter_uses_pacific_day(conn):
    cfg = _cfg(free_daily_calls=2, free_min_interval_seconds=0)
    clock = Clock(datetime(2026, 12, 11, 7, 0, tzinfo=UTC))                # 08:00 italiane, ancora il 10 sul Pacifico
    g = _guard(conn, cfg, clock)
    reply = SimpleNamespace(calls=1, searches=0, tokens_in=0, tokens_out=0)
    g.call(lambda: reply)
    g.call(lambda: reply)
    with pytest.raises(ai_guard.AIBlocked) as e:
        g.call(lambda: reply)
    assert e.value.why == "cap"
    clock.t = datetime(2026, 12, 11, 7, 59, tzinfo=UTC)                    # la mezzanotte italiana è passata da ore: ancora fermo
    with pytest.raises(ai_guard.AIBlocked):
        g.call(lambda: reply)
    clock.t = datetime(2026, 12, 11, 8, 0, 5, tzinfo=UTC)                  # reset del Pacifico: si riparte
    g.call(lambda: reply)
    rows = {r["day"]: r["calls"] for r in conn.execute("SELECT day, calls FROM ai_usage")}
    assert rows == {"2026-12-10": 2, "2026-12-11": 1}


def test_grounding_and_searches_are_zero_with_free_only(conn):
    with transaction(conn):
        for i in range(3):
            _tx(conn, f"Ditta Ignota Finta {chr(65 + i)}")               # incerte: andrebbero al passaggio con ricerca web
    clock, fake = Clock(), ai.FakeProvider()
    cfg = _cfg(grounding=True, daily_searches=100)
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock))
    assert fake.requests and all(not req["grounding"] for req in fake.requests)
    assert r.searches == 0 and r.pass2_keys == 0 and ai_guard.usage(conn, now=clock.now())["searches"] == 0
    with pytest.raises(ai_guard.AIBlocked) as e:                           # anche chiedendola direttamente al guardiano
        _guard(conn, cfg, clock).call(lambda: None, grounding=True, searches=1)
    assert e.value.why == "grounding"
    assert ai.run_ai(conn, ai.FakeProvider(), cfg, dry_run=True).plan["ricerca_web"] is False


def test_tokens_are_read_from_usage_metadata_and_summed(conn):
    assert ai.usage_tokens({"usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 4, "totalTokenCount": 99}}) == (10, 4)
    assert ai.usage_tokens({}) == (0, 0) and ai.usage_tokens({"usageMetadata": {"promptTokenCount": None}}) == (0, 0)
    assert ai.usage_tokens({"usageMetadata": "strano"}) == (0, 0)
    _keys(conn, 2)
    clock = Clock()
    cfg = _cfg(batch_size=1)
    fake = ai.FakeProvider(usage_metadata={"promptTokenCount": 120, "candidatesTokenCount": 30})
    ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock))
    u = ai_guard.usage(conn, now=clock.now())
    assert (u["tokens_in"], u["tokens_out"], u["calls"]) == (240, 60, 2)
    _keys(conn, 1, "Farmacia Finta")
    ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock))    # usageMetadata assente: conta 0
    u = ai_guard.usage(conn, now=clock.now())
    assert (u["tokens_in"], u["tokens_out"], u["calls"]) == (240, 60, 3)


def test_errors_are_recorded_after_the_call(conn):
    _keys(conn, 1)
    clock = Clock()
    cfg = _cfg()
    r = ai.run_ai(conn, ai.FakeProvider(fail=True), cfg, guard=_guard(conn, cfg, clock))
    st, u = ai_guard.state(conn), ai_guard.usage(conn, now=clock.now())
    assert r.errors and u["calls"] == 1 and u["errors"] == 1 and u["rate_limited"] == 0
    assert "errore simulato" in st["last_error"] and st["last_error_at"] and st["suspended_until"] is None


def test_guard_blocks_when_ai_is_off(conn):
    with pytest.raises(ai_guard.AIBlocked) as e:
        ai_guard.Guard(conn, _cfg(enabled=False)).call(lambda: None)
    assert e.value.why == "off" and ai_guard.usage(conn)["calls"] == 0


def test_monthly_totals_sum_daily_rows(conn):
    for day, kw in ((datetime(2026, 11, 30, 20, tzinfo=UTC), dict(calls=7, tokens_in=1000)),
                    (datetime(2026, 12, 2, 20, tzinfo=UTC), dict(calls=3, errors=1, tokens_in=100, tokens_out=20)),
                    (datetime(2026, 12, 9, 20, tzinfo=UTC), dict(calls=5, errors=2, rate_limited=1, tokens_in=50, tokens_out=5))):
        ai_guard.add_usage(conn, now=day, **kw)
    dec = ai_guard.month_totals(conn, "2026-12")
    assert (dec["calls"], dec["errors"], dec["rate_limited"], dec["tokens_in"], dec["tokens_out"]) == (8, 3, 1, 150, 25)
    assert ai_guard.month_totals(conn, "2026-11")["calls"] == 7 and ai_guard.month_totals(conn, "2026-10")["calls"] == 0
    days = ai_guard.month_days(conn, "2026-12")
    assert len(days) == 31 and days[1] == {"day": "2026-12-02", "calls": 3, "errors": 1, "rate_limited": 0,
                                           "tokens_in": 100, "tokens_out": 20}
    assert days[0]["calls"] == 0 and sum(d["calls"] for d in days) == 8
    assert [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ai_%' ORDER BY name")] == \
        ["ai_alerts", "ai_state", "ai_usage"]                               # nessuna tabella mensile


def test_alerts_at_80_percent_and_on_429_are_sent_once_per_day(conn):
    cfg = _cfg(free_daily_calls=5, free_min_interval_seconds=0)
    clock, note = Clock(), FakeNotifier()
    g = _guard(conn, cfg, clock)
    reply = SimpleNamespace(calls=1, searches=0, tokens_in=0, tokens_out=0)
    for _ in range(3):
        g.call(lambda: reply)
    assert ai_guard.send_alerts(conn, [note], cfg, now=clock.now()) == 0 and note.sent == []     # 3 su 5: sotto l'80%
    g.call(lambda: reply)                                                                         # 4 su 5 = 80%
    for _ in range(5):                                                                            # il job gira ogni pochi minuti
        ai_guard.send_alerts(conn, [note], cfg, now=clock.now())
    assert len(note.sent) == 1 and "80%" in note.sent[0].title and "4 su 5" in note.sent[0].body
    g.call(lambda: reply)                                                                         # 5 su 5: nessun secondo avviso

    def boom():
        raise ai.AIRateLimited("HTTP 429: finto")
    conn.execute("DELETE FROM ai_usage")                                                          # libera il tetto per provare il 429
    for _ in range(2):
        with pytest.raises(ai_guard.AIError):
            _guard(conn, cfg, clock).call(boom)                                                   # la seconda è bloccata: sospesa
    for _ in range(5):
        ai_guard.send_alerts(conn, [note], cfg, now=clock.now())
    assert len(note.sent) == 2 and "429" in note.sent[1].title and "12/12/2026 09:00" in note.sent[1].body
    assert [tuple(r) for r in conn.execute("SELECT day, kind FROM ai_alerts ORDER BY kind")] == \
        [("2026-12-11", "quota80"), ("2026-12-11", "rate_limited")]
    assert conn.execute("SELECT COUNT(*) FROM ai_alerts WHERE sent_at IS NULL").fetchone()[0] == 0
    # il giorno dopo (della quota) può partire un nuovo avviso dello stesso tipo
    clock.t = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    g2 = _guard(conn, cfg, clock)
    for _ in range(4):
        g2.call(lambda: reply)
    ai_guard.send_alerts(conn, [note], cfg, now=clock.now())
    ai_guard.send_alerts(conn, [note], cfg, now=clock.now())
    assert len(note.sent) == 3


def test_alert_not_marked_sent_when_channel_fails(conn):
    class Broken(FakeNotifier):
        def send(self, msg):
            raise RuntimeError("canale finto guasto")
    cfg = _cfg(free_daily_calls=1, free_min_interval_seconds=0)
    clock = Clock()
    _guard(conn, cfg, clock).call(lambda: SimpleNamespace(calls=1))
    assert ai_guard.send_alerts(conn, [Broken()], cfg, now=clock.now()) == 0
    good = FakeNotifier()
    assert ai_guard.send_alerts(conn, [good], cfg, now=clock.now()) == 1 and len(good.sent) == 1   # riprova al giro dopo


def test_report_states_for_site_and_app(conn):
    cfg = _cfg(model="gemini-3.8-flash")
    off = ai_guard.report(conn, _cfg(enabled=False), True, now=T0)
    assert off["state"] == "off" and off["state_label"] == "Spenta"
    assert ai_guard.report(conn, cfg, False, now=T0)["state_label"] == "Spenta (manca la chiave)"
    ai_guard.add_usage(conn, calls=16, errors=2, tokens_in=900, tokens_out=100, now=T0)
    d = ai_guard.report(conn, cfg, True, now=T0)
    assert d["state"] == "active" and d["mode"] == {"free_only": True, "model": "gemini-3.8-flash", "fallback_model": None,
                                                    "grounding": False, "min_interval_seconds": 15.0, "key_present": True}
    assert d["today"]["calls"] == 16 and d["today"]["cap"] == 20 and d["today"]["pct"] == 80
    assert d["today"]["resets_at_local"] == "12/12/2026 09:00" and d["month"]["month"] == "2026-12"
    assert d["month"]["calls"] == 16 and d["month"]["tokens_in"] == 900 and len(d["month"]["days"]) == 31
    assert d["last_error"] is None and d["last_429"] is None and "Free tier" in d["reminder"]
    ai_guard.suspend(conn, "limite di richieste del fornitore (HTTP 429)", T0)
    s = ai_guard.report(conn, cfg, True, now=T0)
    assert s["state"] == "suspended" and s["state_label"] == "Sospesa fino alle 12/12/2026 09:00"
    assert s["suspended_until"] == "2026-12-12T08:00:00.000Z" and s["suspended_until_local"] == "12/12/2026 09:00"
    after = ai_guard.report(conn, cfg, True, now=datetime(2026, 12, 12, 8, 1, tzinfo=UTC))
    assert after["state"] == "active" and after["suspended_until"] is None


def test_scheduled_job_respects_suspension_and_sends_alerts(conn):
    from budget.core.categorize.pipeline import run_job
    _keys(conn, 1)
    s = SimpleNamespace(section=lambda name: {"enabled": True} if name == "ai" else {},
                        get=lambda k, d=None: "chiave-finta" if k == "BUDGET_GEMINI_API_KEY" else d)
    ai_guard.suspend(conn, "limite di richieste del fornitore (HTTP 429)")
    ai_guard.add_alert(conn, ai_guard.ALERT_429)
    note = FakeNotifier()
    out = run_job(conn, s, notifiers=[note])                                 # nessuna chiamata di rete: è sospesa
    assert "AI sospesa fino alle" in out and len(note.sent) == 1
    run_job(conn, s, notifiers=[note])
    assert len(note.sent) == 1


def test_max_requests_limits_a_single_run(conn):
    _keys(conn, 5)
    clock = Clock()
    cfg = _cfg(batch_size=1)
    fake = ai.FakeProvider()
    r = ai.run_ai(conn, fake, cfg, guard=_guard(conn, cfg, clock), max_requests=2)
    assert len(fake.requests) == 2 and r.calls == 2 and r.saved == 2
    assert r.stopped == "limite di 2 richieste per questo giro raggiunto"
    assert ai_guard.usage(conn, now=clock.now())["calls"] == 2 and len(ai.keys_new(conn)) == 3
    again = ai.FakeProvider()                                  # il giro dopo riparte da dove si era fermato
    r2 = ai.run_ai(conn, again, cfg, guard=_guard(conn, cfg, clock), max_requests=2)
    assert len(again.requests) == 2 and len(ai.keys_new(conn)) == 1
    rest = ai.FakeProvider()                                   # senza limite per giro: come prima
    r3 = ai.run_ai(conn, rest, cfg, guard=_guard(conn, cfg, clock))
    assert len(rest.requests) == 1 and r3.stopped is None and ai.keys_new(conn) == []
    zero = ai.FakeProvider()
    _keys(conn, 1, "Farmacia Finta")
    assert ai.run_ai(conn, zero, cfg, guard=_guard(conn, cfg, clock), max_requests=0).calls == 0 and zero.requests == []


def test_max_requests_counts_failed_requests_and_never_exceeds_daily_cap(conn):
    _keys(conn, 4)
    clock = Clock()
    cfg = _cfg(batch_size=1)
    bad = ai.FakeProvider(fail=True)                           # anche le richieste fallite contano nel limite del giro
    r = ai.run_ai(conn, bad, cfg, guard=_guard(conn, cfg, clock), max_requests=3)
    assert len(bad.requests) == 3 and r.saved == 0 and "limite di 3 richieste" in r.stopped
    conn.execute("DELETE FROM ai_usage")
    cfg2 = _cfg(batch_size=1, free_daily_calls=2)              # il tetto giornaliero vince sul limite del giro
    fake = ai.FakeProvider()
    r2 = ai.run_ai(conn, fake, cfg2, guard=_guard(conn, cfg2, clock), max_requests=10)
    assert len(fake.requests) == 2 and r2.stopped == "tetto giornaliero di 2 richieste raggiunto"
    limited = ai.FakeProvider(rate_limit_after=0)              # e la sospensione dopo un 429 resta
    conn.execute("DELETE FROM ai_usage")
    r3 = ai.run_ai(conn, limited, cfg, guard=_guard(conn, cfg, clock), max_requests=5)
    assert len(limited.requests) == 1 and "sospesa" in r3.stopped


def test_dry_run_plan_estimates_requests_and_days(conn):
    _keys(conn, 45)
    with transaction(conn):
        _tx(conn, "Bar Finto AA")                              # secondo movimento dello stesso esercente
        _tx(conn, "Mario Rossi Finto", 3000, cat="Bonifico a tuo favore")      # persona: mai inviata
    plan = ai.run_ai(conn, None, _cfg(), dry_run=True, max_requests=2).plan
    assert plan["chiavi_nuove"] == 45 and plan["richieste_passaggio_1"] == 5 and plan["movimenti_coperti"] == 46
    assert plan["giorni_stimati"] == 1 and plan["tetto_richieste"] == 20 and plan["max_richieste_giro"] == 2
    assert ai.run_ai(conn, None, _cfg(batch_size=1, free_daily_calls=10), dry_run=True).plan["giorni_stimati"] == 5
    assert "Rossi" not in str(plan["esempio_dati_inviati"]) and ai_guard.usage(conn)["calls"] == 0


def test_cli_categorizza_max_richieste_option(tmp_path, monkeypatch, capsys):
    """Il comando accetta --max-richieste e lo passa a run_ai; senza l'opzione passa None (comportamento di sempre)."""
    from budget import cli
    seen = []

    def fake_run_ai(conn, provider, cfg, dry_run=False, guard=None, max_requests=None):
        seen.append((provider is None, dry_run, max_requests))
        out = ai.AIRun()
        out.plan = {"chiavi_nuove": 0, "richieste_passaggio_1": 0, "ricerca_web": False, "uso_oggi": {"calls": 0, "searches": 0},
                    "esempio_dati_inviati": [], "giorni_stimati": 0, "movimenti_coperti": 0, "esercenti_per_richiesta": 10,
                    "tetto_richieste": 20, "solo_gratuito": True, "max_richieste_giro": max_requests}
        return out
    monkeypatch.setattr(ai, "run_ai", fake_run_ai)
    monkeypatch.setattr(ai, "build_provider", lambda s, cfg: ai.FakeProvider())
    monkeypatch.setenv("BUDGET_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BUDGET_GEMINI_API_KEY", "chiave-finta")
    (tmp_path / "config.toml").write_text("[ai]\nenabled = true\n")
    assert cli.main(["categorizza", "--max-richieste", "2"]) == 0
    assert cli.main(["categorizza"]) == 0
    assert cli.main(["categorizza", "--dry-run", "--max-richieste", "3"]) == 0
    assert seen == [(False, False, 2), (False, False, None), (True, True, 3)]
    assert "al massimo 3 richieste" in capsys.readouterr().out


def test_scheduled_job_can_be_paused_while_manual_runs_stay_possible(conn):
    from budget.core.categorize.pipeline import run_job
    _keys(conn, 1)
    called = []
    s = SimpleNamespace(section=lambda name: {"enabled": True, "job_enabled": False} if name == "ai" else {},
                        get=lambda k, d=None: "chiave-finta" if k == "BUDGET_GEMINI_API_KEY" else d)
    out = run_job(conn, s)                                     # nessun fornitore creato, nessuna chiamata
    assert out.endswith("job pianificato in pausa ([ai] job_enabled = false)") and ai_guard.usage(conn)["calls"] == 0
    cfg = ai.ai_settings(s)
    assert cfg["job_enabled"] is False and ai.DEFAULTS["job_enabled"] is True
    clock = Clock()
    assert ai.run_ai(conn, ai.FakeProvider(), cfg, guard=_guard(conn, cfg, clock), max_requests=2).saved == 1   # a mano funziona
